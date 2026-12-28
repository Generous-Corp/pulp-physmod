// Exercise the public Pulp hosting API with an actual plug-in bundle. The
// parent is never ordered on-screen and all audio is rendered into memory.
#import <Cocoa/Cocoa.h>
#include <pulp/host/plugin_slot.hpp>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <span>
#include <string_view>

using namespace pulp;
#define REQUIRE(check) do { if (!(check)) { std::fprintf(stderr, "Failed at %d: %s\n", __LINE__, #check); std::exit(1); } } while (0)

namespace {
struct Scenario {
    std::string_view name;
    uint32_t id;
    float scale;
    CGFloat x, y;
    uint8_t note;
};
// Use plain parameter domains. Coordinates belong to the imported 1280x800
// design. A successful hit must update the public host value, then survive a
// complete detach and remount of the editor.
constexpr Scenario scenarios[] = {
    {"BowedString", 4, 100, 89, 567, 57},
    {"Gong", 5, 1, 289, 577, 60},
    {"ModalInstrument", 3, 1, 89, 577, 60},
    {"PulpKit", 2, 100, 89, 577, 36},
    {"PreparedPiano", 19, 100, 489, 570, 60},
    {"VaDrum", 0, 100, 89, 577, 36},
    {"Trumpet", 1, 1, 89, 570, 60},
    {"Woodwind", 1, 1, 89, 570, 67},
};

NSView* studio_view(NSView* view) {
    NSString* type = NSStringFromClass(view.class);
    REQUIRE(![type isEqualToString:@"WKWebView"] && ![type isEqualToString:@"WebView"]);
    if ([type isEqualToString:@"VellumApplicationView"]) return view;
    for (NSView* child in view.subviews)
        if (auto* found = studio_view(child)) return found;
    return nil;
}

float render(host::PluginSlot& slot, int blocks, int note = -1, bool release = false) {
    constexpr int frames = 256;
    std::array<float, frames> left{}, right{};
    float* channels[] = {left.data(), right.data()};
    audio::BufferView<float> out(channels, 2, frames);
    audio::BufferView<const float> in(nullptr, 0, frames);
    midi::MidiBuffer events, returned;
    host::ParameterEventQueue parameters;
    if (note >= 0)
        REQUIRE(events.add(release ? midi::MidiEvent::note_off(0, note)
                                   : midi::MidiEvent::note_on(0, note, 110)));
    float peak = 0;
    for (int block = 0; block < blocks; ++block) {
        left.fill(0);
        right.fill(0);
        returned.clear();
        slot.begin_process();
        slot.process(out, in, events, returned, parameters, frames);
        REQUIRE(slot.process_status() == host::PluginSlot::ProcessStatus::ok);
        events.clear();
        for (auto* channel : channels)
            for (int i = 0; i < frames; ++i) {
                REQUIRE(std::isfinite(channel[i]));
                peak = std::max(peak, std::abs(channel[i]));
            }
    }
    return peak;
}

void exercise(const host::PluginInfo& info, const Scenario& test) {
    std::printf("Opening %s [%s]\n", info.name.c_str(), info.unique_id.c_str());
    auto slot = host::PluginSlot::load(info);
    REQUIRE(slot && slot->is_loaded() && slot->prepare(48000, 256));
    const auto params = slot->parameters();
    REQUIRE(std::any_of(params.begin(), params.end(), [&](const auto& param) { return param.id == test.id; }));
    slot->set_parameter(test.id, test.scale * 0.3f);
    REQUIRE(render(*slot, 2) < 0.001f);
    REQUIRE(slot->has_editor());
    NSWindow* window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 1280, 800)
        styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
    window.releasedWhenClosed = NO;
    const auto mount = [&] {
        auto editor = slot->create_hosted_editor((__bridge void*)window);
        REQUIRE(editor && editor->native_handle);
        REQUIRE(editor->width >= 640 && editor->height >= 400);
        REQUIRE(studio_view((__bridge NSView*)editor->native_handle) != nil);
        REQUIRE(!window.visible);
        return editor;
    };
    auto editor = mount();
    NSView* view = studio_view((__bridge NSView*)editor->native_handle);
    REQUIRE(view.window == window && view.bounds.size.width == 1280 && view.bounds.size.height == 800);
    const auto value = [&] { return slot->get_parameter(test.id) / test.scale; };
    const float before = value();
    std::printf("Initial dial %u = %.5f\n", test.id, before);
    REQUIRE(std::abs(before - 0.30f) < 0.005f);
    const auto event = [&](NSEventType type, CGFloat y) {
        const NSPoint point = [view convertPoint:NSMakePoint(test.x, view.isFlipped ? y : 800 - y)
                                         toView:nil];
        if (type == NSEventTypeLeftMouseDown)
            REQUIRE([window.contentView hitTest:point] == view);
        return [NSEvent mouseEventWithType:type location:point modifierFlags:0
            timestamp:NSProcessInfo.processInfo.systemUptime windowNumber:window.windowNumber
            context:nil eventNumber:0 clickCount:1 pressure:type != NSEventTypeLeftMouseUp];
    };
    // Host automation needs one continuous gesture, even over several
    // process blocks. A succession of one-shot edits is not a drag.
    using Edit = host::PluginParameterEdit;
    std::array<Edit, 128> edits{};
    slot->drain_parameter_edits(edits);
    [view mouseDown:event(NSEventTypeLeftMouseDown, test.y)];
    [view mouseDragged:event(NSEventTypeLeftMouseDragged, test.y - 20)];
    render(*slot, 2);
    [view mouseDragged:event(NSEventTypeLeftMouseDragged, test.y - 40)];
    render(*slot, 2);
    // Drain while the gesture is open. VST3 also emits processor echoes, which
    // the controller may return after a UI edit in the same process block.
    const auto active = slot->drain_parameter_edits(edits);
    REQUIRE(active < edits.size());
    [view mouseUp:event(NSEventTypeLeftMouseUp, test.y - 40)];
    render(*slot, 2);
    const float after = value();
    std::printf("Dragged dial %u = %.5f\n", test.id, after);
    REQUIRE(after - before > 0.15f && after - before < 0.30f);
    const auto count = active + slot->drain_parameter_edits(std::span(edits).subspan(active));
    unsigned began = 0, ended = 0, values = 0;
    bool ordered = true;
    for (size_t i = 0; i < count; ++i) {
        if (edits[i].id != test.id) continue;
        if (edits[i].kind == Edit::Kind::begin_gesture) ++began;
        if (edits[i].kind == Edit::Kind::end_gesture) ++ended;
        if (edits[i].kind == Edit::Kind::value) {
            ++values;
            ordered &= began == 1 && ended == 0;
        }
    }
    std::printf("Automation on %u: %u begin, %u values, %u end, ordered=%d\n",
                test.id, began, values, ended, ordered);
    REQUIRE(slot->dropped_parameter_edit_count() == 0);
    REQUIRE(began == 1 && ended == 1 && values >= 2 && ordered);
    const float peak = render(*slot, 94, test.note);
    const float tail = render(*slot, 188, test.note, true);
    std::printf("Note %u peak %.7f, release peak %.7f\n", test.note, peak, tail);
    REQUIRE(peak > 0.001f && peak <= 1.0f && tail <= 1.0f);
    slot->destroy_hosted_editor(std::move(editor));
    REQUIRE(!studio_view(window.contentView));
    editor = mount();
    REQUIRE(std::abs(value() - after) < 0.005f);
    slot->destroy_hosted_editor(std::move(editor));
    slot->release();
    std::printf("Verified drag, audio and remount for %s\n", info.unique_id.c_str());
}
} // namespace

int main(int argc, char** argv) {
    @autoreleasepool {
        std::setbuf(stdout, nullptr);
        REQUIRE(argc == 2);
        REQUIRE(std::getenv("PULP_AUDIO_DEVICE") && std::string_view(std::getenv("PULP_AUDIO_DEVICE")) == "null");
        [[NSApplication sharedApplication] setActivationPolicy:NSApplicationActivationPolicyProhibited];
        const auto path = std::filesystem::canonical(argv[1]);
        REQUIRE(path.extension() == ".clap" || path.extension() == ".vst3");
        auto format = path.extension() == ".clap" ? host::PluginFormat::CLAP : host::PluginFormat::VST3;
        auto descriptors = host::PluginScanner::scan_bundle(path.string(), format);
        REQUIRE(!descriptors.empty());
        for (const auto& test : scenarios) {
            if (test.name == path.stem().string()) {
                REQUIRE(std::filesystem::equivalent(descriptors.front().path, path));
                exercise(descriptors.front(), test);
                return 0;
            }
        }
        std::fprintf(stderr, "No scenario for %s\n", argv[1]);
        return 2;
    }
}
