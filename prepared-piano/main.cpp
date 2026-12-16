#include "prepared_piano.hpp"
#include <pulp/format/standalone.hpp>
#include <pulp/runtime/log.hpp>
#include <atomic>
#include <csignal>
#include <chrono>
#include <iostream>
#include <thread>

#if defined(PHYSMOD_PREPARED_PIANO_VELLUM)
int run_prepared_piano(int argc, char** argv);
int main(int argc, char** argv) { return run_prepared_piano(argc, argv); }
#else
namespace { std::atomic<bool> quit{false}; void stop(int) { quit.store(true); } }
int main() {
    std::signal(SIGINT, stop);
    std::signal(SIGTERM, stop);
    pulp::format::StandaloneApp app(pulp::examples::create_prepared_piano);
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
#endif
