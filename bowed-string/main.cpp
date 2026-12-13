#include "bowed_string_instrument.hpp"
#include <pulp/format/standalone.hpp>
#include <pulp/runtime/log.hpp>
#include <atomic>
#include <csignal>
#include <chrono>
#include <iostream>
#include <thread>

namespace { std::atomic<bool> quit{false}; void stop(int) { quit.store(true); } }
int main() {
    std::signal(SIGINT, stop);
    std::signal(SIGTERM, stop);
    pulp::format::StandaloneApp app(pulp::examples::create_bowed_string);
    pulp::format::StandaloneConfig config;
    config.sample_rate = 48000.0;
    config.buffer_size = 256;
    config.output_channels = 2;
    config.input_channels = 0;
    app.set_config(config);
    if (!app.start()) { pulp::runtime::log_error("Failed to start standalone app"); return 1; }
    std::cout << "Pulp Physical Modeling standalone running. Press Ctrl+C to quit.\n" << std::flush;
    while (!quit.load()) std::this_thread::sleep_for(std::chrono::milliseconds(100));
    app.stop();
    return 0;
}
