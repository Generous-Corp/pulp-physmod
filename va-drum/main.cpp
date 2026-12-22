#include "va_drum.hpp"
#include <pulp/format/standalone.hpp>
#include <pulp/runtime/log.hpp>
#include <atomic>
#include <csignal>
#include <chrono>
#include <iostream>
#include <thread>
#include <string_view>

#ifdef PHYSMOD_VA_DRUM_VELLUM
std::unique_ptr<pulp::format::Processor> create_vellum_va_drum();
int verify_vellum_va_drum(const char* destination);
#endif
namespace { std::atomic<bool> quit{false}; void stop(int) { quit.store(true); } }
int main([[maybe_unused]] int argc, [[maybe_unused]] char** argv) {
#ifdef PHYSMOD_VA_DRUM_VELLUM
    if ((argc == 2 || argc == 3) && std::string_view(argv[1]) == "--verify-imported-ui")
        return verify_vellum_va_drum(argc == 3 ? argv[2] : nullptr);
#endif
    std::signal(SIGINT, stop);
    std::signal(SIGTERM, stop);
#ifdef PHYSMOD_VA_DRUM_VELLUM
    pulp::format::StandaloneApp app(create_vellum_va_drum);
#else
    pulp::format::StandaloneApp app(pulp::examples::create_va_drum);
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
