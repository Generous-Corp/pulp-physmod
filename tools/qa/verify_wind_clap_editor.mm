// Mount a bundled Physical Studio CLAP editor in a hidden Cocoa parent.
// clang++ -std=c++20 -fobjc-arc -I <sdk>/external/clap/include -framework Cocoa \
//   tools/qa/verify_wind_clap_editor.mm -o build/verify-wind-clap-editor
// build/verify-wind-clap-editor </path/to/bundle.clap> <descriptor-id|--all|--bowed> <descriptor-count>
#import <Cocoa/Cocoa.h>
#include <clap/clap.h>
#include <clap/ext/gui.h>
#include <clap/ext/params.h>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>
#include <string_view>
#include <unordered_set>

#define CHECK(condition) do { if (!(condition)) { fprintf(stderr, "Failed: %s\n", #condition); exit(1); } } while (0)

static NSView* find_studio(NSView* view) {
    if ([NSStringFromClass(view.class) isEqualToString:@"VellumApplicationView"]) return view;
    for (NSView* child in view.subviews) if (auto* studio = find_studio(child)) return studio;
    return nil;
}

static void verify_editor(const clap_plugin_factory_t* factory, const char* descriptor_id,
                          bool bowed = false) {
    @autoreleasepool {
        const clap_host_t host = {
            .clap_version = CLAP_VERSION, .name = "Physical Studio editor verifier",
            .vendor = "Pulp", .url = "https://github.com/Generous-Corp/pulp", .version = "1",
            .get_extension = [](const clap_host_t*, const char*) -> const void* { return nullptr; },
            .request_restart = [](const clap_host_t*) {},
            .request_process = [](const clap_host_t*) {},
            .request_callback = [](const clap_host_t*) {},
        };
        const auto* plugin = factory->create_plugin(factory, &host, descriptor_id);
        CHECK(plugin && plugin->init(plugin));
        auto* params = static_cast<const clap_plugin_params_t*>(plugin->get_extension(plugin, CLAP_EXT_PARAMS));
        auto* gui = static_cast<const clap_plugin_gui_t*>(plugin->get_extension(plugin, CLAP_EXT_GUI));
        CHECK(params && gui && gui->is_api_supported(plugin, CLAP_WINDOW_API_COCOA, false));
        const clap_id preserved_id = bowed ? 5 : 11;
        const clap_id dial_id = bowed ? 4 : 1;
        const double preserved_value = bowed ? 31.0 : 0.31;
        const clap_event_param_value_t preserved = {
            .header = {.size = sizeof(preserved), .space_id = CLAP_CORE_EVENT_SPACE_ID, .type = CLAP_EVENT_PARAM_VALUE},
            .param_id = preserved_id, .note_id = -1, .port_index = -1, .channel = -1, .key = -1, .value = preserved_value,
        };
        const clap_input_events_t input = {
            .ctx = const_cast<clap_event_param_value_t*>(&preserved),
            .size = [](const clap_input_events_t*) -> uint32_t { return 1; },
            .get = [](const clap_input_events_t* events, uint32_t i) -> const clap_event_header_t* {
                return i == 0 ? &static_cast<const clap_event_param_value_t*>(events->ctx)->header : nullptr;
            }
        };
        const clap_output_events_t output = {
            .try_push = [](const clap_output_events_t*, const clap_event_header_t*) -> bool { return true; }
        };
        params->flush(plugin, &input, &output);
        double before = 0, after = 0;
        CHECK(params->get_value(plugin, preserved_id, &before) && std::abs(before - preserved_value) < 0.001);
        CHECK(gui->create(plugin, CLAP_WINDOW_API_COCOA, false));
        const NSRect frame = NSMakeRect(0, 0, 1280, 800);
        NSWindow* host_window = [[NSWindow alloc] initWithContentRect:frame
            styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
        NSView* parent = [[NSView alloc] initWithFrame:frame];
        host_window.contentView = parent;
        const clap_window_t window = {.api = CLAP_WINDOW_API_COCOA, .cocoa = (__bridge void*)parent};
        CHECK(gui->set_parent(plugin, &window));
        CHECK(gui->show(plugin));
        NSView* studio = find_studio(parent);
        CHECK(studio);
        CHECK(params->get_value(plugin, preserved_id, &after) && std::abs(before - after) < 0.001);
        double dial_before = 0, dial_after = 0;
        CHECK(params->get_value(plugin, dial_id, &dial_before));
        const auto event = [&](NSEventType type, CGFloat y) {
            const NSPoint location = [studio convertPoint:NSMakePoint(89, studio.isFlipped ? y : 800 - y)
                                                   toView:nil];
            return [NSEvent mouseEventWithType:type location:location modifierFlags:0
                timestamp:NSProcessInfo.processInfo.systemUptime windowNumber:host_window.windowNumber
                context:nil eventNumber:0 clickCount:1 pressure:type != NSEventTypeLeftMouseUp];
        };
        [studio mouseDown:event(NSEventTypeLeftMouseDown, 570)];
        [studio mouseDragged:event(NSEventTypeLeftMouseDragged, 530)];
        [studio mouseUp:event(NSEventTypeLeftMouseUp, 530)];
        CHECK(params->get_value(plugin, dial_id, &dial_after));
        CHECK(std::abs(dial_after - dial_before - (bowed ? 20.0 : 0.2)) < 0.005);
        CHECK(params->get_value(plugin, preserved_id, &after) && std::abs(before - after) < 0.001);
        printf("%s mounted native editor; preserved parameter %.3f -> %.3f; dial %.3f -> %.3f\n",
               descriptor_id, before, after, dial_before, dial_after);
        gui->destroy(plugin);
        plugin->destroy(plugin);
    }
}

int main(int argc, char** argv) {
    @autoreleasepool {
        CHECK(argc == 4);
        const auto expected_count = std::strtoul(argv[3], nullptr, 10);
        CHECK(expected_count > 0);
        [[NSApplication sharedApplication] setActivationPolicy:NSApplicationActivationPolicyProhibited];
        NSString* path = [NSString stringWithUTF8String:argv[1]];
        NSBundle* bundle = [NSBundle bundleWithPath:path];
        CHECK(bundle.executablePath);
        void* image = dlopen(bundle.executablePath.fileSystemRepresentation, RTLD_NOW | RTLD_LOCAL);
        CHECK(image);
        auto* entry = static_cast<const clap_plugin_entry_t*>(dlsym(image, "clap_entry"));
        CHECK(entry && entry->init(argv[1]));
        auto* factory = static_cast<const clap_plugin_factory_t*>(entry->get_factory(CLAP_PLUGIN_FACTORY_ID));
        CHECK(factory && factory->get_plugin_count(factory) == expected_count);
        const auto selection = std::string_view(argv[2]);
        if (selection == "--all" || selection == "--bowed") {
            std::unordered_set<std::string_view> ids;
            for (uint32_t index = 0; index < expected_count; ++index) {
                const auto* descriptor = factory->get_plugin_descriptor(factory, index);
                CHECK(descriptor && descriptor->id && ids.insert(descriptor->id).second);
                verify_editor(factory, descriptor->id, selection == "--bowed");
            }
        } else {
            verify_editor(factory, argv[2]);
        }
        entry->deinit();
    }
}
