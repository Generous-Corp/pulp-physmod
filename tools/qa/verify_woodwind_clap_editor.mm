// Mount a bundled Woodwind CLAP editor in a hidden Cocoa parent.
// clang++ -std=c++20 -fobjc-arc -I <sdk>/external/clap/include -framework Cocoa \
//   tools/qa/verify_woodwind_clap_editor.mm -o build/verify-woodwind-clap-editor
// build/verify-woodwind-clap-editor </path/to/Woodwind.clap> <descriptor-id>
#import <Cocoa/Cocoa.h>
#include <clap/clap.h>
#include <clap/ext/gui.h>
#include <clap/ext/params.h>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>

#define CHECK(condition) do { if (!(condition)) { fprintf(stderr, "Failed: %s\n", #condition); exit(1); } } while (0)

static NSView* find_studio(NSView* view) {
    if ([NSStringFromClass(view.class) isEqualToString:@"VellumApplicationView"]) return view;
    for (NSView* child in view.subviews) if (auto* studio = find_studio(child)) return studio;
    return nil;
}

int main(int argc, char** argv) {
    @autoreleasepool {
        CHECK(argc == 3);
        [[NSApplication sharedApplication] setActivationPolicy:NSApplicationActivationPolicyProhibited];
        NSString* path = [NSString stringWithUTF8String:argv[1]];
        NSBundle* bundle = [NSBundle bundleWithPath:path];
        CHECK(bundle.executablePath);
        void* image = dlopen(bundle.executablePath.fileSystemRepresentation, RTLD_NOW | RTLD_LOCAL);
        CHECK(image);
        auto* entry = static_cast<const clap_plugin_entry_t*>(dlsym(image, "clap_entry"));
        CHECK(entry && entry->init(argv[1]));
        auto* factory = static_cast<const clap_plugin_factory_t*>(entry->get_factory(CLAP_PLUGIN_FACTORY_ID));
        CHECK(factory && factory->get_plugin_count(factory) == 14);
        const clap_host_t host = {
            .clap_version = CLAP_VERSION, .name = "Woodwind editor verifier",
            .vendor = "Pulp", .url = "https://github.com/Generous-Corp/pulp", .version = "1",
            .get_extension = [](const clap_host_t*, const char*) -> const void* { return nullptr; },
            .request_restart = [](const clap_host_t*) {},
            .request_process = [](const clap_host_t*) {},
            .request_callback = [](const clap_host_t*) {},
        };
        const auto* plugin = factory->create_plugin(factory, &host, argv[2]);
        CHECK(plugin && plugin->init(plugin));
        auto* params = static_cast<const clap_plugin_params_t*>(plugin->get_extension(plugin, CLAP_EXT_PARAMS));
        auto* gui = static_cast<const clap_plugin_gui_t*>(plugin->get_extension(plugin, CLAP_EXT_GUI));
        CHECK(params && gui && gui->is_api_supported(plugin, CLAP_WINDOW_API_COCOA, false));
        const clap_event_param_value_t breath = {
            .header = {.size = sizeof(breath), .space_id = CLAP_CORE_EVENT_SPACE_ID, .type = CLAP_EVENT_PARAM_VALUE},
            .param_id = 11, .note_id = -1, .port_index = -1, .channel = -1, .key = -1, .value = 0.31,
        };
        const clap_input_events_t input = {
            .ctx = const_cast<clap_event_param_value_t*>(&breath),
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
        CHECK(params->get_value(plugin, 11, &before) && std::abs(before - 0.31) < 0.001);
        CHECK(gui->create(plugin, CLAP_WINDOW_API_COCOA, false));
        NSView* parent = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, 1280, 800)];
        const clap_window_t window = {.api = CLAP_WINDOW_API_COCOA, .cocoa = (__bridge void*)parent};
        CHECK(gui->set_parent(plugin, &window));
        CHECK(gui->show(plugin));
        CHECK(find_studio(parent));
        CHECK(params->get_value(plugin, 11, &after) && std::abs(before - after) < 0.001);
        printf("%s mounted native editor; host breath %.3f -> %.3f\n", argv[2], before, after);
        gui->destroy(plugin);
        plugin->destroy(plugin);
        entry->deinit();
    }
}
