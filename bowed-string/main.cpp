#include "bowed_string_instrument.hpp"
#include <pulp/format/standalone.hpp>
#include <pulp/runtime/log.hpp>
#include <algorithm>
#include <atomic>
#include <csignal>
#include <chrono>
#include <charconv>
#include <span>
#include <iostream>
#include <thread>
#include <string_view>
#include <vector>

namespace { std::atomic<bool> quit{false}; void stop(int) { quit.store(true); } }
#ifdef PHYSMOD_VELLUM_EDITOR
namespace pulp::examples {
std::unique_ptr<format::Processor> create_vellum_bowed_string();
int verify_vellum_editor(const char* output_directory, std::span<const uint8_t> section_notes = {}, bool dynamics = false, bool presentation = false, bool burst = false, bool controls = false, bool cello_sweep = false, bool sustained = false);
}
#endif

int main(int argc, char** argv) {
#ifdef PHYSMOD_VELLUM_EDITOR
    if (argc >= 2 && std::string_view(argv[1]) == "--render-cello-controls") {
        if (argc != 3 && argc != 4) {
            std::cerr << "Usage: --render-cello-controls <directory> [MIDI note]\n";
            return 2;
        }
        int note = 45;
        if (argc == 4) {
            const std::string_view token(argv[3]);
            const auto end = token.data() + token.size();
            const auto parsed = std::from_chars(token.data(), end, note);
            if (parsed.ec != std::errc{} || parsed.ptr != end || note < 0 || note > 127) {
                std::cerr << "Invalid MIDI note for --render-cello-controls: " << token << '\n';
                return 2;
            }
        }
        const uint8_t notes[] = {static_cast<uint8_t>(note)};
        return pulp::examples::verify_vellum_editor(argv[2], notes, true, false, false, false, true);
    }
    if (argc == 3 && std::string_view(argv[1]) == "--verify-bow-controls")
        return pulp::examples::verify_vellum_editor(argv[2], {}, false, false, false, true);
    if (argc == 3 && std::string_view(argv[1]) == "--trace-drag-offscreen")
        return pulp::examples::verify_vellum_editor(argv[2], {}, false, true, true);
    if (argc == 3 && std::string_view(argv[1]) == "--verify-sustained-bow")
        return pulp::examples::verify_vellum_editor(argv[2], {}, false, true, true, false, false, true);
    if (argc == 3 && std::string_view(argv[1]) == "--trace-bow")
        return pulp::examples::verify_vellum_editor(argv[2], {}, false, true, false, false, false, true);
    if (argc == 3 && std::string_view(argv[1]) == "--trace-drag")
        return pulp::examples::verify_vellum_editor(argv[2], {}, false, true);
    if (argc == 3 && std::string_view(argv[1]) == "--verify-imported-ui")
        return pulp::examples::verify_vellum_editor(argv[2]);
    const bool dynamics = argc >= 3 && std::string_view(argv[1]) == "--render-section-dynamics";
    if (dynamics || (argc >= 3 && std::string_view(argv[1]) == "--render-section-ab")) {
        std::vector<uint8_t> notes;
        if (argc == 3) notes = {57, 60, 62};
        for (int i = 3; i < argc; ++i) {
            const std::string_view token(argv[i]);
            int note = 0;
            const auto end = token.data() + token.size();
            const auto parsed = std::from_chars(token.data(), end, note);
            if (parsed.ec != std::errc{} || parsed.ptr != end || note < 0 || note > 127) {
                std::cerr << "Invalid MIDI note for --render-section-ab: " << token << '\n';
                return 2;
            }
            if (std::find(notes.begin(), notes.end(), note) == notes.end())
                notes.push_back(static_cast<uint8_t>(note));
        }
        return pulp::examples::verify_vellum_editor(argv[2], notes, dynamics);
    }
#else
    (void)argc;
    (void)argv;
#endif
    std::signal(SIGINT, stop);
    std::signal(SIGTERM, stop);
#ifdef PHYSMOD_VELLUM_EDITOR
    pulp::format::StandaloneApp app(pulp::examples::create_vellum_bowed_string);
#else
    pulp::format::StandaloneApp app(pulp::examples::create_bowed_string);
#endif
    pulp::format::StandaloneConfig config;
    config.sample_rate = 48000.0;
    config.buffer_size = 256;
    config.output_channels = 2;
    config.input_channels = 0;
    config.supports_audio_input = false;
    config.enable_musical_typing_keyboard = true;
    app.set_config(config);
    return app.run_with_editor(false) ? 0 : 1;
}
